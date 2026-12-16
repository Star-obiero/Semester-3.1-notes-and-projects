for(i in 1:5){
  print(i)
}

sales<-c(200,350,150,400,300)

for(amount in sales){
  print(amount)
}

for(amount in sales){
  new_amount<-amount*1.10
  print(new_amount)
}

for(i in 1:5){
  result<-i*2
  print(result)
}

#While loop
number<-1
while(number<=5){
  print(number)
  number<-number+1
}

savings<-1000
target<-5000
deposits<-0

while(savings<target){
  savings<-savings+500
  deposit<-deposits+1
  print(savings)
}
print(deposits)

number<-1
repeat{
  print(number)
  number<-number+1
  
  if (number>5){
    break
  }
}

sales<-c(500,800,300,1200,450,1500)
for(amount in sales){
  if(amount==1200){
    next
  }
  print(amount)
}